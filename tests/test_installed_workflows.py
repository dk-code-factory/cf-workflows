"""Scripted engine-port tests; no controller, helper, container or native runs."""
from collections import Counter
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_admission import Fixture
from test_installed_plans import report
from cf_workflows import admission, derived_package, dk_pr_fix, installed_dispatch, installed_plans
from cf_workflows import installed_workflows, package, runtime_package
from cf_workflows import installed_recovery, installed_workflow_state, recovery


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
        self.pure_padding = 0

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
        # Valid pending coordinates let boundary tests vary retained evidence
        # bytes independently of the unchanged production workflow/helpers.
        if self.pure_padding:
            value['boundaries'] += [{'coordinate': installed_workflows.WORKFLOW + '/padding/' + str(i) + '/' + 'p' * n,
                'kind': 'container', 'identity': '3' * 64, 'status': 'pending_execution_admission'}
                for i, n in enumerate([3900] * (self.pure_padding // 3900) + [self.pure_padding % 3900]) if n]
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
        assert type(saved['schema_version']) is int and saved['schema_version'] == 1
        assert saved['kind'] == 'installed_workflow_request' and 'version' not in saved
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

    def default_dispatch(self):
        self.retained = self.state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(self.context['scope'])
        return installed_dispatch.dispatch(self.context, self.engine)

    def generated_host(self, host):
        # Use the real staging/source-record and dispatcher-manifest writers.
        # The remaining pure transformations match test_package's scripted
        # toolchain: generated host metadata, expanded resources and guidance.
        self.install = runtime_package.stage(self.base / ('generated-' + host))
        descriptor_text = (self.install / 'plugin.yaml').read_text()
        descriptor = package.parse_descriptor(descriptor_text.encode())
        for binding in descriptor['skills']:
            entry = self.install / binding['path']
            entry.write_bytes(entry.read_bytes() + b'\n## Generated invocation guidance\n')
            manifest = package.dispatcher_manifest(self.install, binding, build_modes=True)
            destination = self.install / ('dispatchers/' + binding['name'] + '.json')
            destination.parent.mkdir(exist_ok=True)
            destination.write_bytes(admission.canonical(manifest))
        for name in ('.' + host + '-plugin/plugin.json', 'plugin.json', 'compatibility.json'):
            destination = self.install / name
            destination.parent.mkdir(exist_ok=True)
            destination.write_bytes(b'{}')
        resources = sorted(name for name in derived_package._files(self.install)[0] if name != 'plugin.yaml')
        descriptor_text = descriptor_text.replace('hosts: [codex, claude]', 'hosts: [' + host + ']')
        (self.install / 'plugin.yaml').write_text(descriptor_text.partition('resources:\n')[0]
            + 'resources:\n' + ''.join('    - ' + name + '\n' for name in resources))
        self.state, self.retained = self.base / ('state-' + host), self.base / ('retained-' + host)
        os.environ['XDG_STATE_HOME'] = str(self.state)
        self.engine = Engine(self)
        identity = self.engine.package_identity(root=self.install)
        self.context['scope'].update(original_root=str(self.install), original_digest=identity['digest'])

    def test_generated_hosts_without_supplied_skills_preserve_public_binding_and_reentry(self):
        for host in ('codex', 'claude'):
            with self.subTest(host=host):
                self.generated_host(host)
                # The generated closure deliberately cannot pass a source-only
                # check; dispatch must use the captured source record instead.
                with self.assertRaises(dk_pr_fix.InstallationError):
                    dk_pr_fix.verify_installation(self.install)
                before, _ = derived_package._files(self.install)
                first = self.dispatch()
                self.assertEqual(first['status'], 'complete', first.get('admission', {}).get('error', first))
                self.assertEqual(self.dispatch(), first)
                self.assertEqual(self.engine.calls['start'], 1)
                self.assertEqual(self.engine.calls['configured'], 1)
                self.assertEqual(self.engine.calls['lookup'], 1)
                workflow = self.engine.started[0]
                derived, _ = derived_package._files(Path(workflow['intent']['derived_root']))
                selected = next(binding for binding in json.loads(derived['plugin.yaml'][1])['skills']
                                if binding['name'] == installed_workflows.ENTRY)
                self.assertEqual(selected['workflow'], installed_workflows.WORKFLOW)
                self.assertEqual({name: value for name, value in before.items() if name.startswith('workflows/')},
                                 {name: value for name, value in derived.items() if name.startswith('workflows/')})
                self.assertEqual(derived_package._files(self.install)[0], before)

    def test_generated_hosts_reject_changed_original_or_source_record_before_state(self):
        for host, target in ((host, target) for host in ('codex', 'claude')
                             for target in ('original', 'source-record')):
            with self.subTest(host=host, target=target):
                self.generated_host(host)
                if target == 'original':
                    leaf = self.install / 'workflows/agents/leaf.yaml'
                    leaf.write_bytes(leaf.read_bytes() + b'\n# changed original\n')
                else:
                    source = self.install / 'host/cf_workflows/source-installation.json'
                    record = admission.load_json(source.read_bytes())
                    record['files']['workflows/agents/leaf.yaml'] = '0' * 64
                    source.write_bytes(admission.canonical(record))
                identity = self.engine.package_identity(root=self.install)
                self.context['scope']['original_digest'] = identity['digest']
                result = self.dispatch()
                self.assertEqual(result['status'], 'rejected', result)
                self.assertEqual(result['admission']['error']['path'], 'installation')
                self.assertFalse(self.state.exists())
                self.assertFalse(self.retained.exists())
                self.assertEqual(self.engine.calls, Counter())
                # Each mutation gets a separate installation and state root.
                shutil.rmtree(self.install)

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
            # Address and reply are supported, but this port supplies the read-only package identity.
            expected = 'blocked' if skill in ('dk-pr-feedback-address', 'dk-pr-feedback-reply') else 'rejected'
            self.assertEqual(self.dispatch()['status'], expected)
            self.assertEqual(self.engine.calls['configured'], 0)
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

    def test_default_recovery_audit_backup_restore_and_upgrade_keep_original_lookup(self):
        self.engine.raise_start = True
        self.assertTrue(self.default_dispatch()['uncertain'])
        original = copy.deepcopy(self.engine.started[0])
        before = self.engine.calls.copy()
        found = recovery.audit(self.state / 'cf-workflows')
        self.assertIn('installed_workflow', found['files'].values())
        backup = self.base / 'workflow-backup'
        manifest = recovery.backup(self.state, backup, install=self.install)
        self.assertTrue(any('/workflows/' in name for name in manifest['files']))
        shutil.rmtree(self.state)
        recovery.restore(backup, self.state, install=self.install)
        journal = recovery.upgrade(self.state, install=self.install)
        self.assertEqual(journal['status'], 'applied')
        upgraded_backup = self.base / 'upgrade-backup'
        shutil.copytree(self.state / 'cf-workflows' / journal['backup'], upgraded_backup)
        self.assertEqual(self.engine.calls, before, 'recovery must never call a transport')
        shutil.rmtree(self.state)
        recovery.restore(upgraded_backup, self.state, install=self.install)
        self.engine.found = False
        self.assertTrue(self.default_dispatch()['uncertain'])
        self.engine.found = True
        self.assertEqual(self.default_dispatch()['status'], 'complete')
        self.assertEqual(self.engine.started, [original])
        self.assertEqual(self.engine.calls['configured'], 1)

    def test_workflow_recovery_locks_staging_and_strict_capture_refusal(self):
        self.assertEqual(self.default_dispatch()['status'], 'complete')
        [path] = list((self.retained / 'workflows').glob('*.json'))
        lock = path.with_suffix('.lock')
        backup = self.base / 'workflow-backup'
        before = self.engine.calls.copy()
        with lock.open('rb') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(recovery.RecoveryError, 'stop installed dispatcher'):
                recovery.backup(self.state, backup, install=self.install)
        saved = derived_package.read(path)
        mutations = (
            lambda v: v.update(schema_version=True),
            lambda v: v.update(schema_version='1'),
            lambda v: v.update(schema_version=2),
            lambda v: v.update(kind='installed_session_request'),
            lambda v: v.pop('kind'),
            lambda v: (v.pop('kind'), v.update(version=v.pop('schema_version'))),
            lambda v: v.update(unexpected=True),
            lambda v: v.update(attempted=1),
            lambda v: v['binding'].update(request_inputs_digest='wrong'),
            lambda v: v['binding']['pure'].update(inputs_digest='a' * 64),
            lambda v: v['binding']['pure'].update(request_digest='a' * 64),
            lambda v: v['binding']['identity'].update(version='99.0.0'),
            lambda v: v['configured'].update(selected_role='replacement'),
            lambda v: v['workflow']['intent'].update(derived_root='/outside/captured/tree'),
            lambda v: v['binding'].update(unexpected=True),
        )
        for mutate in mutations:
            changed = copy.deepcopy(saved)
            mutate(changed)
            derived_package.write(path, changed)
            with self.subTest(mutate=mutate), self.assertRaises(recovery.RecoveryError):
                recovery.audit(self.state / 'cf-workflows')
            with self.subTest(mutate=mutate):
                self.assertIn(self.default_dispatch()['status'], ('rejected', 'blocked'))
        derived_package.write(path, saved)
        staging = path.parent / '.pending-abandoned'
        staging.write_bytes(b'incomplete workflow reservation')
        manifest = recovery.backup(self.state, backup, install=self.install)
        self.assertFalse(any('.pending-' in name or name.endswith('.lock') for name in manifest['files']))
        shutil.rmtree(self.state)
        recovery.restore(backup, self.state, install=self.install)
        self.assertFalse(staging.exists())
        self.assertEqual(self.engine.calls, before)
        self.assertEqual(self.default_dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_large_configuration_refs_bind_full_inputs_without_duplicate_payload(self):
        configuration = self.configuration()
        configuration['admission']['evidence_refs'] = ['r' * 1024] * 1200
        self.context['request']['inputs']['configuration'] = configuration
        self.engine.configured = {'unused_report_payload': 'x' * (1 << 20)}
        self.engine.raise_start = True
        self.assertTrue(self.dispatch()['uncertain'])
        [path] = list((self.retained / 'workflows').glob('*.json'))
        saved = derived_package.read(path)
        self.assertLess(path.stat().st_size, 20000)
        self.assertEqual(saved['binding']['request_inputs_digest'], admission.digest(self.context['request']['inputs']))
        self.assertNotIn('request_inputs', saved['binding'])
        self.assertNotIn('request_document', saved['binding'])
        self.assertNotIn('unused_report_payload', saved['configured'])
        self.assertEqual(self.dispatch()['status'], 'complete')
        configuration['admission']['evidence_refs'][-1] = 'changed'
        self.assertEqual(self.dispatch()['status'], 'rejected')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_oversized_initial_capture_refuses_before_reservation_or_configured_inspection(self):
        self.engine.pure_padding = 1000000
        with patch.object(dk_pr_fix, 'stage_request', side_effect=AssertionError('must not stage')):
            result = self.dispatch()
        self.assertEqual(result['status'], 'rejected', result)
        self.assertIn('byte bound', result['error']['message'])
        self.assertFalse(list((self.retained / 'workflows').glob('*.json')))
        self.assertEqual(self.engine.calls['configured'], 0)
        self.assertEqual(self.engine.calls['start'], 0)

    def test_large_continuations_keep_content_reference_and_lookup_after_lost_ack(self):
        self.request['continuations'] = [{'name': 'review', 'amount': 1, 'authorization': {
            'request_id': 'grant-' + str(i), 'instruction': 'i' * 64000, 'source': 's' * 64000}} for i in range(5)]
        self.engine.raise_start = True
        self.assertTrue(self.default_dispatch()['uncertain'])
        reference = self.engine.started[0]['intent']['inputs']['request']
        [document] = list(self.state.rglob(Path(reference).name))
        self.assertGreater(document.stat().st_size, 600000)
        self.assertEqual(hashlib.sha256(document.read_bytes()).hexdigest(), Path(reference).stem)
        [path] = list((self.retained / 'workflows').glob('*.json'))
        self.assertLess(path.stat().st_size, 20000)
        recovery.audit(self.state / 'cf-workflows')
        self.assertEqual(self.default_dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_exact_record_boundary_refuses_before_staging_and_reopens_unattempted(self):
        # Tune only scripted pure evidence to place the initial record just below
        # the reader limit while adding configured evidence would exceed it.
        self.engine.pure_padding = 970000
        self.engine.configured = {'diagnostics': ['temporary refusal']}
        self.assertEqual(self.dispatch()['status'], 'rejected')
        [path] = list((self.retained / 'workflows').glob('*.json'))
        saved = derived_package.read(path)
        size = path.stat().st_size
        delta = installed_workflow_state.MAX_RECORD_BYTES - size - 2000
        self.engine.pure_padding += delta - (delta // 3900) * 180
        # Recreate only this unattempted fixture so the exact pure capture can be
        # retuned; production reentry must never replace an existing capture.
        path.unlink()
        self.assertEqual(self.dispatch()['status'], 'rejected')
        saved = derived_package.read(path)
        # Size checks use canonical UTF-8 bytes, exactly the retained reader's bound.
        maximum = len(admission.canonical(saved))
        with patch.object(installed_workflow_state, 'MAX_RECORD_BYTES', maximum + 100), \
             patch.object(dk_pr_fix, 'stage_request', side_effect=AssertionError('must not stage before bound')):
            self.engine.configured = {}
            self.assertEqual(self.dispatch()['status'], 'rejected')
        self.assertFalse(derived_package.read(path)['attempted'])
        self.assertEqual(self.engine.calls['start'], 0)
        # The original unattempted reservation remains reader-compatible. With
        # its actual byte allowance it can proceed once and recover by lookup.
        self.engine.raise_start = True
        self.assertTrue(self.dispatch()['uncertain'])
        self.assertLessEqual(path.stat().st_size, 1 << 20)
        self.assertGreater(path.stat().st_size, (1 << 20) - 10000)
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)
