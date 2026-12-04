"""Scripted engine-port tests; no controller, helper, container or native runs."""
from collections import Counter
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_admission import Fixture
from test_installed_plans import report
from cf_workflows import admission, derived_package, dk_pr_fix, installed_dispatch, installed_plans
from cf_workflows import installed_workflows, package, runtime_package


class Engine:
    def __init__(self, case):
        self.case, self.calls = case, Counter()
        self.started = []
        self.raise_start = False
        self.found = True
        self.status = 'succeeded'
        self.outputs = {'complete': True, 'provisional': False}
        self.ready = True
        self.mutate = None
        self.configured = {}

    def read_asset(self, name):
        return (self.case.install / name).read_bytes()

    def package_identity(self, *, root):
        files, _ = derived_package._files(Path(root))
        raw = (Path(root) / 'plugin.yaml').read_bytes()
        descriptor = json.loads(raw) if raw.startswith(b'{') else package.parse_descriptor(raw)
        return {'digest': admission.digest({name: [mode, hashlib.sha256(data).hexdigest()]
                    for name, (mode, data) in files.items()}), 'host_digest': '2' * 64,
                'name': descriptor['name'], 'version': descriptor['version'],
                'engine_version': descriptor['engine-version'], 'skill': installed_workflows.ENTRY,
                'workflow': installed_workflows.WORKFLOW}

    def inspect_workflow_pure_v1(self, *, workflow):
        self.calls['pure'] += 1
        scope = workflow['intent']['scope']
        value = report(original_package_digest=scope['original_digest'],
            derived_package_digest=workflow['intent']['derived_digest'], host_digest=scope['host_digest'],
            request_digest=scope['request_digest'], workspace_digest=hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            config_sha256=hashlib.sha256((self.case.repo / 'agents.yml').read_bytes()).hexdigest(),
            inputs_digest=installed_plans.inputs_digest(workflow['intent']['inputs']),
            boundaries=[{'coordinate': installed_workflows.WORKFLOW + '/feedback/prepare',
                'kind': 'container', 'identity': '3' * 64, 'status': 'pending_execution_admission'}],
            occurrences=[])
        value['identity'] = admission.digest(value)
        return value

    def inspect_workflow(self, *, workflow):
        self.calls['configured'] += 1
        # Reservation already exists, before the first configured-engine call.
        [path] = list((self.case.retained / 'workflows').glob('*.json'))
        assert not derived_package.read(path)['attempted']
        return {'version': 1, 'bound': True, 'pending': True, 'admitted': False,
                'selection_binding': 'actual-configured-runner', 'selected_role': 'selected',
                'selected_runtime': installed_plans.CODEX_RUNTIME, 'identity': '4' * 64, **self.configured}

    def projection(self, workflow):
        scope = workflow['intent']['scope']
        return {'version': 1, 'run_id': '5' * 32, 'status': self.status,
            'package': self.package_identity(root=workflow['intent']['derived_root']),
            'provenance': {'version': 1, 'request_id': scope['request_id'],
                'request_digest': scope['request_digest'], 'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
                'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
                'skill': installed_workflows.ENTRY, 'purpose': 'workflow'}}

    def start_workflow(self, *, workflow):
        self.calls['start'] += 1
        self.started.append(copy.deepcopy(workflow))
        [path] = list((self.case.retained / 'workflows').glob('*.json'))
        saved = derived_package.read(path)
        assert saved['attempted'] and saved['workflow'] == workflow
        assert 'expected_pure_identity' in workflow and 'expected_identity' in workflow
        request = workflow['intent']['inputs']['request']
        assert any(self.case.state.rglob(Path(request).name))
        if self.raise_start:
            raise RuntimeError('lost POST acknowledgement')
        return self.projection(workflow)

    def lookup_workflow(self, *, workflow):
        self.calls['lookup'] += 1
        assert workflow == self.started[0]
        return {'found': True, 'retained': self.projection(workflow)} if self.found else {'found': False}

    def workflow_status(self, *, workflow, run_id):
        self.calls['status'] += 1
        return {'version': 1, 'workflow': self.projection(workflow),
            'plan_identity': workflow['expected_identity'],
            'terminal': self.status in ('succeeded', 'failed', 'canceled', 'skipped'),
            'succeeded': self.status == 'succeeded'}

    def read_workflow_result(self, *, workflow, run_id):
        self.calls['result'] += 1
        value = self.workflow_status(workflow=workflow, run_id=run_id)
        value['ready'] = self.ready
        if self.ready:
            value['outputs'] = copy.deepcopy(self.outputs)
        if self.mutate:
            self.mutate(value)
        return value

    def read_workflow_gates(self, *, workflow, run_id):
        self.calls['gates'] += 1
        return {'version': 1, 'session': self.projection(workflow),
                'plan_identity': workflow['expected_identity'], 'gates': []}


class FeedbackRead(Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'installed')
        self.state, self.retained = self.base / 'state', self.base / 'retained'
        self.environment = patch.dict(os.environ, {'XDG_STATE_HOME': str(self.state)})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        (self.repo / 'agents.yml').write_text('agent-runtime: selected\n')
        self.deployment['agents'] = {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}
        self.engine = Engine(self)
        identity = self.engine.package_identity(root=self.install)
        self.context = {'version': 1, 'skill': installed_workflows.ENTRY, 'scope': {
            'version': 1, 'skill': installed_workflows.ENTRY, 'request_id': 'original',
            'workspace': str(self.repo), 'original_root': str(self.install),
            'original_digest': identity['digest'], 'host_digest': identity['host_digest'], 'request_digest': '6' * 64},
            'request': {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
                'request': self.request, 'deployment': self.deployment, 'configuration': None, 'phase': 'run'}}}

    def dispatch(self):
        # Exercise the installed ingress, with the same explicit temporary state
        # root the real transport would choose from its enclosing request key.
        original = installed_workflows.FeedbackReadTransport.__init__
        def initialize(port, *args, **kwargs):
            kwargs['retained_root'] = self.retained
            original(port, *args, **kwargs)
        with patch.object(installed_workflows.FeedbackReadTransport, '__init__', initialize):
            return installed_dispatch.dispatch(self.context, self.engine)

    def test_original_public_binding_one_start_and_unchanged_reentry(self):
        before, _ = derived_package._files(self.install)
        first = self.dispatch()
        self.assertEqual(first['status'], 'complete', first)
        self.assertIs(first['complete'], True)
        self.assertIs(first['provisional'], False)
        second = self.dispatch()
        self.assertEqual(second, first)
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(self.engine.calls['configured'], 1)
        self.assertEqual(self.engine.calls['lookup'], 1)
        workflow = self.engine.started[0]
        self.assertEqual(workflow['intent']['inputs']['request'].split('/')[0], 'requests')
        derived, _ = derived_package._files(Path(workflow['intent']['derived_root']))
        self.assertEqual({name: value for name, value in before.items() if name.startswith('workflows/')},
                         {name: value for name, value in derived.items() if name.startswith('workflows/')})
        self.assertEqual(derived_package._files(self.install)[0], before)

    def test_success_is_independent_of_false_or_provisional_application_result(self):
        self.engine.outputs = {'complete': False, 'provisional': True}
        result = self.dispatch()
        self.assertEqual(result['status'], 'settled', result)
        self.assertFalse(result['complete'])
        self.assertTrue(result['provisional'])
        self.engine.ready = False
        result = self.dispatch()
        self.assertEqual(result['status'], 'blocked', result)
        self.assertNotIn('complete', result)

    def test_running_and_failed_roots_never_invent_application_completion(self):
        self.engine.status, self.engine.ready = 'running', False
        result = self.dispatch()
        self.assertEqual(result['status'], 'waiting', result)
        self.assertEqual(result['gates']['gates'], [])
        self.assertNotIn('complete', result)
        self.engine.status = 'failed'
        result = self.dispatch()
        self.assertEqual(result['status'], 'blocked', result)
        self.assertNotIn('complete', result)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_uncertain_start_is_lookup_only_even_when_original_is_missing(self):
        self.engine.raise_start = True
        self.assertTrue(self.dispatch()['uncertain'])
        self.engine.found = False
        self.assertTrue(self.dispatch()['uncertain'])
        self.engine.found = True
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(self.engine.calls['configured'], 1)

    def test_wrong_root_capture_plan_lifecycle_and_untyped_outputs_refuse(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        for mutation in (
            lambda v: v.update(version=True),
            lambda v: v.update(plan_identity='7' * 64),
            lambda v: v['workflow'].update(run_id='8' * 32),
            lambda v: v['workflow']['package'].update(workflow='workflows/main.yml'),
            lambda v: v['workflow']['provenance'].update(request_digest='9' * 64),
            lambda v: v.update(terminal=False),
            lambda v: v.update(succeeded=False),
            lambda v: v.update(outputs={}),
            lambda v: v['outputs'].update(complete='true'),
            lambda v: v['outputs'].update(provisional=True),
        ):
            self.engine.mutate = mutation
            with self.subTest(mutation=mutation):
                result = self.dispatch()
                self.assertIn(result['status'], ('rejected', 'blocked'), result)
                self.assertNotIn('complete', result)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_reentry_observes_original_capture_without_current_config_or_source_admission(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        (self.repo / 'agents.yml').write_text('agent-runtime: changed\n')
        (self.repo / 'AGENTS.md').write_text('Replacement workspace guidance.\n')
        leaf = self.install / 'workflows/agents/leaf.yaml'
        leaf.write_bytes(leaf.read_bytes() + b'\n# replaced current installation\n')
        with patch.object(self.engine, 'inspect_workflow_pure_v1', side_effect=AssertionError('fresh admission')):
            with patch.object(installed_workflows.FeedbackReadTransport, 'verify_installation',
                              side_effect=AssertionError('current installation')):
                self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(self.engine.calls['configured'], 1)
        self.assertEqual(self.engine.calls['pure'], 2)

    def test_changed_user_request_or_scope_refuses_original_without_restarting(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.request['instructions'] += 'A different user request.'
        result = self.dispatch()
        self.assertIn(result['status'], ('blocked', 'rejected'), result)
        self.request['instructions'] = '  Fix the flaky test exactly as discussed.\n'
        self.context['scope']['request_digest'] = 'a' * 64
        result = self.dispatch()
        self.assertIn(result['status'], ('blocked', 'rejected'), result)
        self.context['scope']['request_digest'] = '6' * 64
        self.context['request']['inputs']['configuration'] = {'schema_version': 1, 'scopes': []}
        result = self.dispatch()
        self.assertIn(result['status'], ('blocked', 'rejected'), result)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_other_routes_options_writes_and_unsupported_runtime_refuse_before_start(self):
        inputs = self.context['request']['inputs']
        for skill in ('dk-pr-fix', 'dk-pr-feedback-address', 'dk-pr-feedback-reply'):
            self.context['skill'] = self.context['scope']['skill'] = skill
            self.assertEqual(self.dispatch()['status'], 'rejected')
        self.context['skill'] = self.context['scope']['skill'] = installed_workflows.ENTRY
        inputs['entry_inputs'] = {'options': {'invented': True}}
        self.assertEqual(self.dispatch()['status'], 'rejected')
        inputs.pop('entry_inputs')
        inputs['request']['authorizations'] = {'reply': {'request_id': 'forged'}}
        self.assertEqual(self.dispatch()['status'], 'rejected')
        inputs['request']['authorizations'] = {}
        self.deployment['agents']['selected']['provider'] = admission.CLAUDE_PROVIDER
        result = self.dispatch()
        self.assertEqual(result['status'], 'rejected', result)
        self.assertIn('selected_runtime', str(result))
        self.assertEqual(self.engine.calls['start'], 0)

    def test_configured_refusal_and_missing_result_port_never_start(self):
        self.engine.configured = {'bound': False}
        result = self.dispatch()
        self.assertEqual(result['status'], 'rejected', result)
        self.engine.read_workflow_result = None
        result = self.dispatch()
        self.assertEqual(result['status'], 'rejected', result)
        self.assertEqual(result['error']['path'], 'workflow_result_api')
        self.assertEqual(self.engine.calls['start'], 0)

    def test_result_read_failure_keeps_attempted_original_and_never_starts_again(self):
        original = self.engine.read_workflow_result
        def unavailable(**kwargs):
            raise RuntimeError('result temporarily unavailable')
        self.engine.read_workflow_result = unavailable
        self.assertIn(self.dispatch()['status'], ('blocked', 'rejected'))
        self.engine.read_workflow_result = original
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)
        [path] = list((self.retained / 'workflows').glob('*.json'))
        self.assertTrue(derived_package.read(path)['attempted'])

    def test_changed_retained_workflow_bytes_hold_without_regeneration(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        leaf = Path(self.engine.started[0]['intent']['derived_root']) / 'workflows/agents/leaf.yaml'
        leaf.write_bytes(leaf.read_bytes() + b'\n# changed retained leaf\n')
        before = leaf.read_bytes()
        self.assertIn(self.dispatch()['status'], ('blocked', 'rejected'))
        self.assertEqual(leaf.read_bytes(), before)
        self.assertEqual(self.engine.calls['start'], 1)
