"""Installed CI preset and result rules over literal records and read ports.

No package, repository, session, registry or workflow reservation is created.
The integration suite retains public capture, original-run recovery and clocks.
"""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import (admission, dk_ci, installed_dispatch, installed_plans, installed_recovery,
                          installed_workflow_state as state, installed_workflows, derived_package, scoped_admission)

PR = 'https://github.com/owner/repo/pull/7'
INPUTS = ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
          'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns')


def scope():
    return {'version': 1, 'skill': 'dk-ci', 'request_id': 'original', 'workspace': '/unit/repository',
            'original_root': '/unit/install', 'original_digest': '1' * 64, 'host_digest': '2' * 64,
            'request_digest': '3' * 64}


def context():
    return {'version': 1, 'skill': 'dk-ci', 'scope': scope(), 'request': {'inputs': {
        'schema_version': 1, 'kind': 'cf-workflows-admission', 'phase': 'run',
        'request': {'pr': PR, 'instructions': 'Observe CI.'}, 'configuration': None,
        'deployment': {'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                       'agents': {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}}}}}


def prepared():
    return {'semantic_required': False, 'custom': {'skills': [], 'prompts': [], 'preferences': []},
            'original': {'pr': {'url': PR}, 'logical_run': 'ci-original', 'authorizations': {}},
            'tasks': [], 'stages': [{'kind': 'ci', 'phase': 'tasks', 'id': 'stage_1'}], 'adapters': {},
            'prompts': [], 'preferences': [], 'effective_permissions': {'rerun_ci': {'effective': False}},
            'limits': {**admission.DEFAULTS['limits'], 'ci_repairs_per_cycle': 0},
            'options': {key: {'value': copy.deepcopy(value), 'source': 'default'}
                        for key, value in dk_ci.PRESET.items()}}


def identity():
    return {'digest': '4' * 64, 'host_digest': scope()['host_digest'], 'name': admission.SUITE,
            'version': '1.0.0', 'engine_version': '0.5.0', 'skill': 'dk-ci', 'workflow': 'workflows/ci.yml'}


def transport():
    value = object.__new__(installed_workflows.CIObservationTransport)
    value.context = context()
    value.contract = state.contract('dk-ci')
    value.identity = identity()
    value._caller_deadline = None
    value.engine = Mock(spec=['read_workflow_result', 'read_workflow_gates'])
    return value


def projection(status='succeeded'):
    original = scope()
    return {'version': 1, 'run_id': 'b' * 32, 'status': status, 'package': identity(), 'provenance': {
        'version': 1, 'request_id': original['request_id'], 'request_digest': original['request_digest'],
        'workspace_digest': hashlib.sha256(original['workspace'].encode()).hexdigest(),
        'source_digest': original['original_digest'], 'host_digest': original['host_digest'],
        'skill': 'dk-ci', 'purpose': 'workflow'}}


def observation(status='succeeded', ready=True):
    terminal = status in ('succeeded', 'failed', 'canceled', 'skipped')
    value = {'version': 1, 'workflow': projection(status), 'plan_identity': 'c' * 64,
             'terminal': terminal, 'succeeded': status == 'succeeded', 'ready': ready}
    if ready:
        value['outputs'] = {'complete': True, 'ready': False, 'provisional': False}
    return value


def reservation():
    original = scope()
    root = Path('/unit/state/installed-sessions') / installed_recovery.request_key(original)
    capture = identity()
    key = admission.digest({'source': original['original_digest'], 'host': original['host_digest'],
                            'skill': 'dk-ci', 'target': 'workflows/ci.yml'})
    inputs = {'request': 'requests/' + 'd' * 64 + '.json', 'tasks': [{'stage': 'ci'}],
              'finalizers': [], 'reviewers': [], 'adapters': {},
              'limits': {**admission.DEFAULTS['limits'], 'ci_repairs_per_cycle': 0},
              'permissions': {'rerun_ci': False}, 'ci': copy.deepcopy(dk_ci.ENTRY['options']),
              'merge_method': 'merge', 'accounts': [], 'settings': {}, 'resources': [], 'turns': 8}
    pure = {'version': 1, 'kind': 'dispatcher-plan-pure-v1', 'selection_binding': 'captured-config-only',
            'execution_authority': 'none', 'local_runtime': 'not_checked', 'live_conformance': 'not_checked',
            'policy_revision': scoped_admission.POLICY_REVISION, 'bound': True, 'pending': True, 'admitted': False,
            'selected_role': 'selected', 'selected_runtime': installed_plans.CODEX_RUNTIME,
            'identity': 'e' * 64, 'config_sha256': '5' * 64, 'sources_digest': '6' * 64,
            'inputs_digest': installed_plans.inputs_digest(inputs), 'original_package_digest': original['original_digest'],
            'derived_package_digest': capture['digest'], 'host_digest': original['host_digest'],
            'request_digest': original['request_digest'],
            'workspace_digest': hashlib.sha256(original['workspace'].encode()).hexdigest(), 'occurrences': [],
            'boundaries': [{'coordinate': 'workflows/ci.yml/jobs/observe/steps/0', 'kind': 'container',
                            'identity': '7' * 64, 'status': 'pending_execution_admission'}]}
    workflow = {'intent': {'scope': original, 'derived_root': str(root / 'packages' / key),
                           'derived_digest': capture['digest'], 'inputs': inputs,
                           'secret_refs': {'github_token': installed_plans.SECRET_REFERENCE}},
                'expected_pure_identity': pure['identity']}
    configured = {'version': 1, 'bound': True, 'pending': True, 'admitted': False,
                  'selection_binding': 'actual-configured-runner', 'selected_role': 'selected',
                  'selected_runtime': installed_plans.CODEX_RUNTIME, 'identity': 'c' * 64}
    value = {'schema_version': 1, 'kind': 'installed_workflow_request', 'attempted': True,
             'binding': {'scope': original, 'prepared_digest': '8' * 64, 'workflow': copy.deepcopy(workflow),
                         'pure': pure, 'request_inputs_digest': '9' * 64, 'identity': capture},
             'workflow': {**workflow, 'expected_identity': configured['identity']}, 'configured': configured}
    return value, root, original


class StopBeforeTransport(BaseException):
    pass


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed CI rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class EntryRules(RuleCase):
    def test_remote_grants_and_invocation_overrides_refuse_before_shared_admission(self):
        request = {'pr': PR, 'instructions': 'Observe CI.'}
        changes = [{'request': {**request, 'authorizations': {action: {
            'request_id': 'explicit', 'instruction': 'Do it.', 'source': 'chat:1'}}}}
            for action in ('rerun_ci', 'approve_fork_ci', 'merge', 'reply', 'push')]
        changes += [{'invocation': invocation} for invocation in (
            {'options': {'tasks': []}}, {'permissions': {'rerun_ci': True}}, {'skills': [{'id': 'lint'}]},
            {'prompts': [{'id': 'custom', 'text': 'Change behavior.'}]})]
        with patch.object(dk_ci.dk_pr_fix, 'preflight', side_effect=StopBeforeTransport('valid admission boundary')) as source:
            for change in changes:
                with self.subTest(change=change):
                    result = dk_ci.preflight(**{'request': request, 'deployment': {}, 'repository': Path('/unit/repository'),
                                               'transport': Mock(spec=[]), **change})
                    self.assertEqual(result['preflight'], 'rejected')
                    self.assertIn(result['error']['path'], ('request.authorizations', 'invocation'))
            source.assert_not_called()
            with self.assertRaisesRegex(StopBeforeTransport, 'valid admission boundary'):
                dk_ci.preflight(request=request, deployment={}, repository=Path('/unit/repository'), transport=Mock(spec=[]))

    def test_every_bounded_option_rejects_booleans_out_of_bounds_and_unknown_values(self):
        for name, (low, high) in dk_ci.BOUNDS.items():
            for valid in (low, high):
                self.assertEqual(dk_ci.check_options({name: valid})[name], {'value': valid, 'source': 'invocation'})
            for value in (True, low - 1, high + 1):
                with self.subTest(name=name, value=value), self.assertRaises(admission.AdmissionError) as error:
                    dk_ci.check_options({name: value})
                self.assertEqual(error.exception.path, 'options.' + name)
        with self.assertRaisesRegex(admission.AdmissionError, 'unsupported option'):
            dk_ci.check_options({'unknown': 1})

    def test_assignment_controls_unknown_envelope_and_wrong_entry_refuse_before_transport(self):
        cases = []
        supplied = context()
        supplied['request']['inputs']['request']['assignment_contract'] = 'cf-initial-assignment-v1'
        cases.append(supplied)
        for field, value in (('entry_inputs', {'controls': {'turns': 1}}), ('component_controls', True),
                             ('workflow_inputs', {'tasks': []})):
            supplied = context()
            supplied['request']['inputs'][field] = value
            cases.append(supplied)
        supplied = context()
        supplied['scope']['skill'] = 'dk-pr-fix'
        cases.append(supplied)
        engine = Mock(spec=['read_workflow_result'])
        with patch.object(installed_workflows, 'CIObservationTransport', side_effect=StopBeforeTransport('valid transport boundary')) as source:
            for supplied in cases:
                with self.subTest(supplied=supplied):
                    self.assertEqual(installed_dispatch.dispatch(supplied, engine)['status'], 'rejected')
            source.assert_not_called()
            with self.assertRaisesRegex(StopBeforeTransport, 'valid transport boundary'):
                installed_dispatch.dispatch(context(), engine)


class PresetRules(RuleCase):
    def test_fixed_stage_tasks_repairs_reviewers_and_permissions_are_guarded(self):
        port = transport()
        self.assertIsNone(port._check_prepared(prepared()))
        mutations = [lambda v: v['stages'].append({'kind': 'ci', 'phase': 'finalizers'}),
                     lambda v: v['tasks'].append({'kind': 'inspection', 'adapter': 'read-feedback', 'resources': []}),
                     lambda v: v['limits'].update(ci_repairs_per_cycle=1),
                     lambda v: v['options']['reviewers'].update(value=['review']),
                     lambda v: v['effective_permissions']['rerun_ci'].update(effective=True)]
        for mutate in mutations:
            value = prepared()
            mutate(value)
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError):
                port._check_prepared(value)

    def test_semantic_and_selected_supplied_skill_inputs_cannot_enter_observation(self):
        port = transport()
        self.assertIsNone(port._check_prepared(prepared()))
        for field in ('skills', 'prompts', 'preferences'):
            value = prepared()
            value['custom'][field] = ['custom-one']
            with self.subTest(field=field), self.assertRaisesRegex(admission.AdmissionError, 'accepts no custom inputs'):
                port._check_prepared(value)
        value = prepared()
        value['semantic_required'] = True
        with self.assertRaisesRegex(admission.AdmissionError, 'accepts no custom inputs'):
            port._check_prepared(value)


class ResultRules(RuleCase):
    def test_allowed_boolean_results_preserve_completion_and_readiness(self):
        port = transport()
        for complete, ready, provisional in ((False, False, False), (False, False, True),
                                             (True, False, False), (True, False, True), (True, True, False)):
            result = observation()
            result['outputs'] = {'complete': complete, 'ready': ready, 'provisional': provisional}
            port.engine.read_workflow_result.return_value = result
            accepted = port.observe({'expected_identity': 'c' * 64}, projection())
            self.assertEqual(accepted['status'], 'complete' if complete else 'settled')
            self.assertEqual({key: accepted[key] for key in ('complete', 'ready', 'provisional')}, result['outputs'])
            self.assertNotIn('clean_review', accepted)

    def test_missing_extra_nonboolean_and_inconsistent_readiness_refuse(self):
        port = transport()
        valid = observation()['outputs']
        self.assertEqual(port._outputs({'outputs': valid}), valid)
        cases = [{key: value for key, value in valid.items() if key != name} for name in valid]
        cases += [{**valid, 'clean_review': True}, {**valid, 'complete': 1}, {**valid, 'ready': 'true'},
                  {**valid, 'provisional': 0}, {'complete': False, 'ready': True, 'provisional': False},
                  {'complete': True, 'ready': True, 'provisional': True}]
        for outputs in cases:
            with self.subTest(outputs=outputs), self.assertRaises(admission.AdmissionError):
                port._outputs({'outputs': outputs})

    def test_result_run_workflow_source_host_scope_plan_and_lifecycle_match_the_original(self):
        port = transport()
        self.assertEqual(port._observation(observation(), {'expected_identity': 'c' * 64}, 'b' * 32, result=True), observation())
        mutations = [lambda v: v.update(plan_identity='a' * 64), lambda v: v['workflow'].update(run_id='a' * 32),
            lambda v: v['workflow']['package'].update(workflow='workflows/main.yml'),
            lambda v: v['workflow']['package'].update(skill='dk-pr-fix'),
            lambda v: v['workflow']['package'].update(digest='a' * 64),
            lambda v: v['workflow']['package'].update(host_digest='a' * 64),
            lambda v: v['workflow']['provenance'].update(source_digest='a' * 64),
            lambda v: v['workflow']['provenance'].update(host_digest='a' * 64),
            lambda v: v['workflow']['provenance'].update(workspace_digest='a' * 64),
            lambda v: v['workflow']['provenance'].update(skill='dk-pr-fix'),
            lambda v: v.update(terminal=False), lambda v: v.update(succeeded=False)]
        for mutate in mutations:
            value = observation()
            mutate(value)
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError):
                port._observation(value, {'expected_identity': 'c' * 64}, 'b' * 32, result=True)

    def test_running_gates_and_unreadable_terminal_roots_never_claim_completion(self):
        port = transport()
        workflow = {'expected_identity': 'c' * 64}
        port.engine.read_workflow_gates.return_value = {'version': 1, 'session': projection('running'),
                                                       'plan_identity': 'c' * 64, 'gates': []}
        for status in ('running', 'succeeded', 'failed', 'canceled'):
            port.engine.read_workflow_result.return_value = observation(status, ready=False)
            result = port.observe(workflow, projection(status))
            self.assertEqual(result['status'], 'waiting' if status == 'running' else 'blocked')
            self.assertNotIn('complete', result)
            self.assertNotIn('outputs', result['workflow_result'])
            if status == 'running':
                self.assertIn('gates', result)


class ReservationRules(RuleCase):
    def test_retained_ci_shape_scope_and_capture_substitutions_refuse(self):
        valid, root, original = reservation()
        self.assertEqual(state.validate(valid, root, original)[1], root)
        mutations = [lambda v: v['workflow']['intent']['inputs'].update(tasks=[]),
            lambda v: v['workflow']['intent']['inputs'].update(adapters={'unexpected': {}}),
            lambda v: v['workflow']['intent']['inputs']['limits'].update(ci_repairs_per_cycle=1),
            lambda v: v['workflow']['intent']['inputs']['permissions'].update(rerun_ci=True),
            lambda v: v['workflow']['intent']['inputs'].update(assignment_contract='legacy'),
            lambda v: v['workflow']['intent'].update(derived_root='/unit/foreign'),
            lambda v: v['configured'].update(selected_runtime='foreign'),
            lambda v: v['binding']['pure'].update(identity='a' * 64)]
        for mutate in mutations:
            value = copy.deepcopy(valid)
            mutate(value)
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError):
                state.validate(value, root, original)

    def test_contracts_stay_exact_and_ci_is_never_a_configuration_session(self):
        expected = {'dk-pr-feedback-read': ('workflows/feedback-read.yml', ('complete', 'provisional')),
            'dk-pr-feedback-address': ('workflows/feedback-address.yml', ('complete', 'provisional')),
            'dk-pr-feedback-reply': ('workflows/feedback-reply.yml', ('complete', 'provisional')),
            'dk-pr-fix': ('workflows/main.yml', ('complete', 'ready', 'provisional', 'clean_review'))}
        for entry, (workflow, outputs) in expected.items():
            contract = state.contract(entry)
            self.assertEqual((contract.workflow, contract.outputs), (workflow, outputs))
        self.assertEqual(state.contract('dk-ci').required_inputs, INPUTS)
        value, root, original = reservation()
        session = {'intent': {**{key: value['workflow']['intent'][key]
                                for key in ('scope', 'derived_root', 'derived_digest')}, 'inputs': {}},
                   'correlation_key': 'original',
                   'purpose': 'configuration', 'result_workflow': 'workflows/configure-explain.yml',
                   'result_job': 'explain', 'result_step': 'session', 'expected_pure_identity': 'a' * 64}
        with self.assertRaisesRegex(admission.AdmissionError, 'unsupported installed session skill'):
            installed_recovery.session(session, False, root, original)

    def audit(self, receipt):
        value, root, original = reservation()
        key = Path(value['workflow']['intent']['derived_root']).name
        outer = root / 'outer-request.json'
        workflow = root / 'workflows' / (root.name + '.json')
        captured = root / 'packages' / (key + '.json')
        values = {outer: {'schema_version': 1, 'kind': 'installed_outer_request', 'scope': original},
                  workflow: value, captured: receipt}
        def glob(path, pattern):
            if path == root / 'workflows' and pattern == '*.json':
                return iter([workflow])
            if path == root / 'packages' and pattern in ('*.json', '*'):
                return iter([captured])
            return iter([])
        with patch.object(Path, 'exists', lambda path: path == outer), patch.object(Path, 'glob', glob), \
                patch.object(Path, 'is_dir', return_value=False), patch.object(derived_package, 'read', side_effect=values.__getitem__):
            return installed_recovery.audit(root)

    def test_independent_receipt_corruption_cannot_hide_behind_a_valid_reservation(self):
        value, _, _ = reservation()
        key = Path(value['workflow']['intent']['derived_root']).name
        valid = {'schema_version': 1, 'key': key, 'identity': value['binding']['identity']}
        self.assertIsNone(self.audit(valid))
        mutations = [lambda v: v.update(key='a' * 64), lambda v: v['identity'].update(skill='dk-pr-fix'),
            lambda v: v['identity'].update(workflow='workflows/main.yml'),
            lambda v: v['identity'].update(workflow='workflows/feedback-reply.yml'),
            lambda v: v['identity'].update(host_digest='a' * 64), lambda v: v['identity'].update(digest='a' * 64)]
        for mutate in mutations:
            value = copy.deepcopy(valid)
            mutate(value)
            with self.subTest(value=value), self.assertRaises((ValueError, admission.AdmissionError)):
                self.audit(value)
