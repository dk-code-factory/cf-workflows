"""Original main-root intent and lifecycle recovery at the typed engine boundary."""
import copy
import hashlib
from pathlib import Path
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, installed_dispatch, installed_workflow
from tests.test_admission import Fixture
from tests.test_installed_plans import report


class Port:
    def __init__(self, case):
        self.case, self.calls, self.run = case, [], None
        self.lose, self.status, self.bad = False, 'running', None
        self.bad_gates = None

    def inspect_workflow_pure_v1(self, *, workflow):
        self.calls.append('pure')
        return report(inputs_digest=installed_workflow.installed_plans.inputs_digest(workflow['intent']['inputs']),
            config_sha256=hashlib.sha256((self.case.repo / 'agents.yml').read_bytes()).hexdigest(),
            workspace_digest=hashlib.sha256(str(self.case.repo).encode()).hexdigest())

    def inspect_workflow(self, *, workflow):
        self.calls.append('configured')
        return {'bound': True, 'pending': True, 'admitted': False,
            'selected_role': 'selected', 'selected_runtime': 'codex-app-server@0.172.0',
            'selection_binding': 'actual-configured-runner', 'identity': '4' * 64}

    def projection(self, workflow):
        scope = workflow['intent']['scope']
        return {'version': 1, 'run_id': 'c' * 32, 'status': self.status,
            'package': {'name': 'cf-workflows', 'version': '0.1.1', 'engine_version': '0.2.14',
                'skill': 'dk-pr-fix', 'workflow': 'workflows/main.yml',
                'digest': workflow['intent']['derived_digest'], 'host_digest': scope['host_digest']},
            'provenance': {'version': 1, 'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
                'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
                'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
                'skill': 'dk-pr-fix', 'purpose': 'workflow'}}

    def start_workflow(self, *, workflow):
        self.calls.append('start')
        if self.lose == 'before':
            raise RuntimeError('lost before effect')
        self.run = self.projection(workflow)
        if self.lose:
            raise RuntimeError('lost acknowledgement after effect')
        return copy.deepcopy(self.run)

    def lookup_workflow(self, *, workflow):
        self.calls.append('lookup')
        return {'found': self.run is not None, 'retained': copy.deepcopy(self.run)}

    def workflow_status(self, *, workflow, run_id):
        self.calls.append('status')
        value = {'version': 1, 'workflow': self.projection(workflow),
            'plan_identity': workflow['expected_identity'], 'terminal': self.status in
                ('succeeded', 'failed', 'canceled', 'skipped'), 'succeeded': self.status == 'succeeded'}
        if self.bad:
            path, replacement = self.bad
            current = value
            for part in path[:-1]:
                current = current[part]
            current[path[-1]] = replacement
        return value

    def read_workflow_gates(self, *, workflow, run_id):
        self.calls.append('gates')
        value = {'version': 1, 'session': self.projection(workflow),
                 'plan_identity': workflow['expected_identity'], 'gates': []}
        if self.bad_gates:
            path, replacement = self.bad_gates
            current = value
            for part in path[:-1]:
                current = current[part]
            current[path[-1]] = replacement
        return value


class MainWorkflow(Fixture):
    def setUp(self):
        super().setUp()
        self.deployment['agents'] = {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'workspace-write'}}
        (self.repo / 'agents.yml').write_text('agent-runtime: selected\n')
        self.context = {'version': 1, 'skill': 'dk-pr-fix', 'scope': {'version': 1, 'skill': 'dk-pr-fix',
            'request_id': 'outer', 'workspace': str(self.repo), 'original_root': str(dk_pr_fix.INSTALL),
            'original_digest': '1' * 64, 'host_digest': '1' * 64, 'request_digest': '1' * 64}}
        self.engine = Port(self)
        staging = patch.object(installed_workflow.derived_package, 'stage',
            return_value=(str(self.base / 'captured'), {'digest': '1' * 64, 'engine_version': '0.2.14', 'version': '0.1.1'}))
        staging.start()
        self.addCleanup(staging.stop)
        self.stage_request = patch.object(installed_workflow.dk_pr_fix, 'stage_request').start()
        self.addCleanup(patch.stopall)

    def transport(self, invocation=None):
        transport = installed_workflow.WorkflowTransport(self.context, self.engine, roots=self.roots,
            install=dk_pr_fix.INSTALL, retained_root=self.base / 'retained',
            read_asset=lambda name: admission.bootstrap_bytes())
        admitted = transport.structural_admission(request=self.request, configuration=None,
            invocation=invocation, deployment=self.deployment, roles=self.roles, roots=self.roots)
        if admitted['preflight'] != 'admitted':
            return transport, admitted
        projection = dk_pr_fix.workflow_projection(admitted['snapshot'])
        return transport, {'inputs': projection['inputs'], 'state': {}}

    def test_default_main_binds_pending_full_graph_without_validator_or_skills(self):
        transport, prepared = self.transport()
        self.assertEqual(transport.workflow['intent']['inputs'], prepared['inputs'])
        self.assertEqual(prepared['inputs']['tasks'], admission.DEFAULTS['tasks'])
        self.assertEqual(prepared['inputs']['finalizers'], admission.DEFAULTS['finalizers'])
        self.assertEqual(self.engine.calls, ['pure'])
        result = transport.execute(prepared)
        self.assertEqual(result['status'], 'waiting')
        self.assertEqual(result['run_id'], 'c' * 32)
        self.assertEqual(self.engine.calls, ['pure', 'configured', 'start', 'status', 'gates'])
        self.stage_request.assert_called_once_with(prepared)

    def test_lost_start_after_effect_reopens_one_original_root(self):
        self.engine.lose = True
        transport, prepared = self.transport()
        self.assertTrue(transport.execute(prepared)['uncertain'])
        transport, prepared = self.transport()
        result = transport.execute(prepared)
        self.assertEqual(result['run_id'], 'c' * 32)
        self.assertEqual(self.engine.calls.count('start'), 1)
        self.assertEqual(self.engine.calls.count('configured'), 1)
        self.assertEqual(self.engine.calls.count('lookup'), 1)

    def test_missing_lookup_after_uncertain_start_never_authorizes_replacement(self):
        self.engine.lose = 'before'
        transport, prepared = self.transport()
        transport.execute(prepared)
        for _ in range(2):
            transport, prepared = self.transport()
            self.assertEqual(transport.execute(prepared)['phase'], 'reconciliation')
        self.assertEqual(self.engine.calls.count('start'), 1)
        self.assertEqual(self.engine.calls.count('configured'), 1)
        self.assertEqual(self.engine.calls.count('lookup'), 2)

    def test_terminal_engine_success_does_not_claim_application_completion_or_readiness(self):
        self.engine.status = 'succeeded'
        transport, prepared = self.transport()
        result = transport.execute(prepared)
        self.assertEqual(result['status'], 'engine_complete')
        self.assertTrue(result['engine_succeeded'])
        self.assertEqual(result['application_completion'], 'pending')
        self.assertIsNone(result['ready'])
        transport, prepared = self.transport()
        self.assertEqual(transport.execute(prepared), result)
        self.assertEqual(self.engine.calls.count('start'), 1)

    def test_changed_original_request_rejects_before_replacement_start(self):
        transport, prepared = self.transport()
        transport.execute(prepared)
        self.context['scope']['request_digest'] = 'f' * 64
        _, blocked = self.transport()
        self.assertEqual(blocked['preflight'], 'blocked')
        self.assertIn('original scope', blocked['error']['message'])
        self.assertEqual(self.engine.calls.count('start'), 1)

    def test_changed_captured_inputs_reject_before_lookup_or_start(self):
        transport, prepared = self.transport()
        transport.execute(prepared)
        transport, prepared = self.transport({'options': {'turns': 9}})
        with self.assertRaisesRegex(admission.AdmissionError, 'intent changed'):
            transport.execute(prepared)
        self.assertNotIn('lookup', self.engine.calls)
        self.assertEqual(self.engine.calls.count('start'), 1)

    def test_custom_inputs_reject_before_plan_or_validator_effects(self):
        _, rejected = self.transport({'prompts': [{'id': 'custom', 'slot': 'task', 'text': 'Custom.'}]})
        self.assertEqual(rejected['preflight'], 'rejected')
        self.assertEqual(rejected['error']['path'], 'custom')
        self.assertEqual(self.engine.calls, [])

    def test_fresh_lifecycle_reads_reject_foreign_or_inconsistent_evidence(self):
        transport, prepared = self.transport()
        transport.execute(prepared)
        for bad in ((('workflow', 'run_id'), 'd' * 32),
                    (('workflow', 'provenance', 'request_id'), 'foreign'),
                    (('workflow', 'provenance', 'purpose'), 'validation'),
                    (('workflow', 'package', 'digest'), 'e' * 64),
                    (('workflow', 'package', 'engine_version'), '0.2.12'),
                    (('plan_identity',), 'f' * 64), (('terminal',), True), (('succeeded',), True)):
            with self.subTest(bad=bad):
                self.engine.bad = bad
                transport, prepared = self.transport()
                with self.assertRaises(admission.AdmissionError):
                    transport.execute(prepared)
        self.assertEqual(self.engine.calls.count('start'), 1)
        self.assertEqual(self.engine.calls.count('status'), 9)

    def test_failed_root_remains_original_and_blocks(self):
        self.engine.status = 'failed'
        transport, prepared = self.transport()
        result = transport.execute(prepared)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['engine_status'], 'failed')
        self.assertTrue(result['engine_terminal'])
        self.assertFalse(result['engine_succeeded'])
        self.assertIsNone(result['ready'])

    def test_interrupted_and_attention_roots_keep_engine_recovery_semantics(self):
        transport, prepared = self.transport()
        root = transport.execute(prepared)['run_id']
        for state, status in (('interrupted', 'waiting'), ('needs_attention', 'blocked'), ('running', 'waiting')):
            self.engine.status = state
            transport, prepared = self.transport()
            result = transport.execute(prepared)
            self.assertEqual((result['run_id'], result['engine_status'], result['status']), (root, state, status))
            self.assertFalse(result['engine_terminal'])
            self.assertFalse(result['engine_succeeded'])
        self.assertEqual(self.engine.calls.count('start'), 1)
        self.assertEqual(self.engine.calls.count('lookup'), 3)

    def test_original_main_gate_read_rejects_foreign_root_plan_and_malformed_list(self):
        transport, prepared = self.transport()
        transport.execute(prepared)
        for bad in ((('session', 'run_id'), 'd' * 32), (('plan_identity',), 'e' * 64),
                    (('version',), True), (('gates',), {}), (('gates',), [None])):
            with self.subTest(bad=bad):
                self.engine.bad_gates = bad
                transport, prepared = self.transport()
                with self.assertRaises(admission.AdmissionError):
                    transport.execute(prepared)
        self.assertEqual(self.engine.calls.count('start'), 1)

    def test_ingress_rejects_caller_selected_engine_coordinates_before_effects(self):
        class ClosedEngine:
            def __getattr__(self, name):
                raise AssertionError('unexpected engine operation: ' + name)
        for field, value in (('workflow', 'workflows/main.yml'), ('run_id', 'd' * 32),
                             ('expected_identity', 'e' * 64), ('command', ['anything']), ('phase', 'resume')):
            with self.subTest(field=field):
                context = copy.deepcopy(self.context)
                context['request'] = {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
                    'phase': 'run', 'request': self.request, 'deployment': self.deployment,
                    'configuration': None, field: value}}
                result = installed_dispatch.dispatch(context, ClosedEngine())
                self.assertEqual(result['status'], 'rejected', result)
        self.context['skill'] = self.context['scope']['skill'] = 'dk-pr-review'
        self.context['request'] = {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
            'phase': 'run', 'request': self.request, 'deployment': self.deployment, 'configuration': None}}
        result = installed_dispatch.dispatch(self.context, ClosedEngine())
        self.assertEqual((result['status'], result['error']['path']), ('rejected', 'inputs.phase'))

    def test_retained_attempt_without_exact_plan_identity_never_looks_up_or_starts(self):
        transport, prepared = self.transport()
        transport.execute(prepared)
        path = self.base / 'retained/workflows/main.json'
        record = admission.load_json(path.read_bytes())
        del record['workflow']['expected_identity']
        path.write_bytes(admission.canonical(record))
        transport, prepared = self.transport()
        with self.assertRaisesRegex(admission.AdmissionError, 'plan identity'):
            transport.execute(prepared)
        self.assertNotIn('lookup', self.engine.calls)
        self.assertEqual(self.engine.calls.count('start'), 1)
