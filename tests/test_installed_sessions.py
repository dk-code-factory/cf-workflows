"""Original-claim recovery across asynchronous and lost dispatcher responses."""
import copy
import hashlib
import json
import os
import threading
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import admission, configuration, configuration_binding, derived_package, dk_pr_fix
from cf_workflows import installed_dispatch, installed_sessions, semantic
from cf_workflows.configuration import SessionPending


class Port:
    def __init__(self):
        self.calls = []
        self.run = None
        self.ready = False
        self.lose = False
        self.result_lose = False
        self.evidence = {'version': 1, 'identity': 'a' * 64, 'bound': True, 'pending': False,
            'admitted': True, 'selected_role': 'native', 'selected_runtime': 'claude-sdk',
            'selection_binding': 'captured-config-only',
            'occurrences': [{'effective_controls': {'model': 'configured-model'}}]}
        self.policy = {'grant': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
             'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []}, 'agent': 'worker-1',
             'invocation_id': 'invocation-1', 'task_attempt_id': 'attempt-1',
             'session_fingerprint': 'f' * 64, 'formatting_tool': True}

    def inspect_plan_pure_v1(self, *, session):
        self.calls.append('pure')
        return copy.deepcopy(self.evidence)

    def inspect_plan(self, *, session):
        self.calls.append('configured')
        return {**self.evidence, 'identity': 'b' * 64, 'selection_binding': 'actual-configured-runner'}

    def lookup_session(self, *, session):
        self.calls.append('lookup')
        return {'found': self.run is not None, **({'retained': self.run} if self.run else {})}

    def start_session(self, *, session):
        self.calls.append('start')
        if self.lose == 'before':
            raise RuntimeError('lost before acknowledgement')
        self.run = {'run_id': 'c' * 32, 'status': 'running'}
        if self.lose:
            raise RuntimeError('lost after effect')
        return self.run

    def session_result(self, *, session, run_id):
        self.calls.append('result')
        if self.result_lose:
            self.result_lose = False
            raise RuntimeError('lost result response')
        return {'version': 1, 'session': self.run, 'plan_identity': session['expected_identity'],
            'ready': self.ready, 'definition_sha256': hashlib.sha256(b'definition').hexdigest(),
            'agent': 'worker-1', 'task_attempt_id': 'attempt-1', 'invocation_id': 'invocation-1',
            'model': 'configured-model', 'policy': self.policy,
            'structured': {'explanation': 'Captured settings.', 'citations': [],
                           'tool_policy': {'grant': {'mode': 'FORGED'}}}}


class Sessions(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.context = {'skill': 'dk-config', 'scope': {'request_id': 'request-1',
            'original_root': str(self.root / 'installed'), 'workspace': str(self.root / 'workspace'),
            'original_digest': '1' * 64, 'host_digest': '2' * 64, 'request_digest': '3' * 64}}
        self.task = {'skill': 'cf-workflows:dk-config', 'mode': 'explain', 'provider': admission.CLAUDE_PROVIDER,
                     'claim': 'cfg-explain-original', 'agent': 'native', 'role': 'leaf',
                     'definition_sha256': '4' * 64, 'native': {}, 'readable': {}}
        self.port = Port()
        for target, replacement in (
            ('cf_workflows.installed_sessions.derived_package.stage',
             lambda *args: (str(self.root / 'derived'), {'digest': '5' * 64, 'engine_version': '0.2.5'})),
            ('cf_workflows.installed_sessions.scoped_admission.binding',
             lambda report, **kwargs: {'model': report['occurrences'][0]['effective_controls']['model']}),
            ('cf_workflows.installed_sessions.configuration_binding.check_definition', lambda *a, **k: None),
            ('cf_workflows.installed_sessions.configuration_binding.session_inputs',
             lambda task, roots: {'input': {'assignment': task}}),
            ('cf_workflows.installed_sessions.admission.definition_bytes', lambda *a, **k: b'definition')):
            patcher = patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def transport(self, **options):
        transport = installed_sessions.EngineTransport(self.context, self.port, roots={},
            install=self.root / 'installed', retained_root=self.root / 'retained', **options)
        transport.prepare_admission({'local': True})
        return transport

    def test_inspection_stops_before_configured_lifecycle_or_claim_receipt(self):
        transport = self.transport(inspect_only=True)
        with self.assertRaises(SessionPending) as pending:
            transport.native_session(self.task)
        self.assertEqual(pending.exception.status, 'inspected')
        self.assertEqual(self.port.calls, ['pure', 'pure'])
        self.assertFalse((self.root / 'retained/sessions').exists())

    def test_async_result_reopens_original_claim_and_preserves_policy_authority(self):
        with self.assertRaises(SessionPending):
            self.transport().native_session(self.task)
        self.port.ready = True
        result = self.transport().native_session(self.task)
        self.assertEqual(self.port.calls.count('start'), 1)
        self.assertEqual(self.port.calls.count('configured'), 1)
        self.assertEqual(self.port.calls.count('lookup'), 1)
        self.assertEqual(result['observation']['tool_policy'], self.port.policy)
        self.assertEqual(result['output']['tool_policy']['grant']['mode'], 'FORGED')
        self.assertEqual(result['observation']['claim'], self.task['claim'])

    def test_ready_original_reference_survives_enclosing_status_finalization(self):
        self.port.ready = True
        running = self.transport().native_session(self.task)
        self.assertEqual(self.port.run['status'], 'running')
        self.port.run['status'] = 'succeeded'
        succeeded = self.transport().native_session(self.task)
        self.assertEqual(self.port.calls.count('start'), 1)
        self.assertEqual(self.port.calls.count('configured'), 1)
        self.assertEqual(self.port.calls.count('lookup'), 1)
        self.assertEqual(self.port.calls.count('result'), 2)
        self.assertEqual(succeeded['output'], running['output'])
        self.assertEqual(succeeded['observation'], running['observation'])
        self.assertEqual(succeeded['result_ref'], running['result_ref'])

    def test_reference_keeps_other_evidence_and_unknown_fields_on_fresh_reads(self):
        self.port.ready = True
        original = self.port.session_result
        change = None
        raw_reads = []
        def result(**arguments):
            value = copy.deepcopy(original(**arguments))
            value.update(physical_run_id='physical-original', selected_role='native',
                         definition_name='leaf', future_result_binding={'value': 'original'})
            value['session'].update(package={'digest': 'd' * 64},
                                    provenance={'request_digest': 'e' * 64}, future_binding='original')
            if change is not None:
                path, replacement = change
                target = value
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = replacement
            raw_reads.append(copy.deepcopy(value))
            return value
        with patch.object(self.port, 'session_result', side_effect=result):
            baseline = self.transport().native_session(self.task)
            for change in (
                    (('physical_run_id',), 'another-physical'),
                    (('selected_role',), 'another-role'),
                    (('definition_name',), 'another-definition'),
                    (('structured', 'explanation'), 'Changed original output.'),
                    (('policy', 'session_fingerprint'), 'a' * 64),
                    (('session', 'package', 'digest'), 'b' * 64),
                    (('session', 'provenance', 'request_digest'), 'c' * 64),
                    (('future_result_binding', 'value'), 'changed'),
                    (('session', 'future_binding'), 'changed')):
                with self.subTest(field=change[0]):
                    changed = self.transport().native_session(self.task)
                    self.assertNotEqual(changed['result_ref'], baseline['result_ref'])
        self.assertEqual(self.port.calls.count('start'), 1)
        self.assertEqual(self.port.calls.count('result'), 10)
        self.assertTrue(all(value['session']['status'] == 'running' for value in raw_reads))

    def test_successful_reference_does_not_cache_or_bypass_later_result_checks(self):
        self.port.ready = True
        self.transport().native_session(self.task)
        original = self.port.session_result
        for path, replacement, pending in (
                (('plan_identity',), 'foreign', False),
                (('session', 'run_id'), 'foreign', False),
                (('definition_sha256',), 'f' * 64, False),
                (('model',), 'foreign-model', False),
                (('policy', 'invocation_id'), 'foreign', False),
                (('session', 'status'), 'failed', False),
                (('ready',), False, True)):
            def changed(**arguments):
                value = copy.deepcopy(original(**arguments))
                target = value
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = replacement
                return value
            with self.subTest(field=path), patch.object(self.port, 'session_result', side_effect=changed):
                with self.assertRaises((RuntimeError, SessionPending)) as raised:
                    self.transport().native_session(self.task)
                self.assertEqual(isinstance(raised.exception, SessionPending), pending)
        self.assertEqual(self.port.calls.count('start'), 1)
        self.assertEqual(self.port.calls.count('result'), 8)

    def test_lost_ack_after_effect_recovers_original_without_start(self):
        self.port.lose = True
        with self.assertRaises(SessionPending):
            self.transport().native_session(self.task)
        self.port.ready = True
        self.transport().native_session(self.task)
        self.assertEqual(self.port.calls.count('start'), 1)
        self.assertEqual(self.port.calls.count('lookup'), 1)

    def test_lost_result_response_reopens_the_completed_original(self):
        self.port.ready = True
        self.port.result_lose = True
        with self.assertRaisesRegex(RuntimeError, 'lost result response'):
            self.transport().native_session(self.task)
        result = self.transport().native_session(self.task)
        self.assertEqual(result['observation']['session_id'], 'worker-1')
        self.assertEqual(self.port.calls.count('start'), 1)
        self.assertEqual(self.port.calls.count('result'), 2)

    def test_lost_ack_without_retained_run_remains_hold_after_reopen(self):
        self.port.lose = 'before'
        for _ in range(2):
            with self.assertRaises(SessionPending) as pending:
                self.transport().native_session(self.task)
            self.assertTrue(pending.exception.evidence['uncertain'])
        self.assertEqual(self.port.calls.count('start'), 1)
        self.assertEqual(self.port.calls.count('configured'), 1)

    def test_changed_claim_content_and_changed_structural_controls_reject_before_start(self):
        with self.assertRaises(SessionPending):
            self.transport().native_session(self.task)
        changed = {**self.task, 'instructions': 'Changed original assignment.'}
        with self.assertRaisesRegex(RuntimeError, 'different original content'):
            self.transport().native_session(changed)
        transport = self.transport()
        self.port.evidence['occurrences'][0]['effective_controls']['model'] = 'another-model'
        with self.assertRaisesRegex(RuntimeError, 'controls differ'):
            transport.native_session(self.task)
        self.assertEqual(self.port.calls.count('start'), 1)

    def test_prepared_request_survives_configured_inspection_failure(self):
        def fail(*, session):
            self.port.calls.append('configured')
            raise RuntimeError('configured inspection response lost')
        with patch.object(self.port, 'inspect_plan', fail):
            with self.assertRaisesRegex(RuntimeError, 'inspection response lost'):
                self.transport().native_session(self.task)
            changed = {**self.task, 'claim': 'another-valid-claim'}
            with self.assertRaisesRegex(RuntimeError, 'different original content'):
                self.transport().native_session(changed)
        with self.assertRaises(SessionPending):
            self.transport().native_session(self.task)
        self.assertEqual(self.port.calls.count('configured'), 2)
        self.assertEqual(self.port.calls.count('start'), 1)

    def test_failed_original_is_blocked_on_reopen_without_replacement(self):
        with self.assertRaises(SessionPending):
            self.transport().native_session(self.task)
        for status in ('failed', 'canceled', 'skipped', 'succeeded', 'interrupted'):
            self.port.run['status'] = status
            with self.subTest(status=status):
                with self.assertRaises(RuntimeError) as failure:
                    self.transport().native_session(self.task)
                self.assertNotIsInstance(failure.exception, SessionPending)
        self.assertEqual(self.port.calls.count('start'), 1)
        self.assertEqual(self.port.calls.count('configured'), 1)

    def test_result_policy_attempt_mismatch_rejects_business_forgery(self):
        self.port.ready = True
        self.port.policy['invocation_id'] = 'foreign-invocation'
        with self.assertRaisesRegex(RuntimeError, 'policy identities differ'):
            self.transport().native_session(self.task)
        self.assertEqual(self.port.calls.count('start'), 1)


class DerivedPackages(unittest.TestCase):
    def test_selects_existing_workflow_preserves_host_and_missing_original_holds(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'installed'
            (source / 'host').mkdir(parents=True)
            (source / 'host/main.py').write_text('def dispatch(context, engine): pass\n')
            (source / 'workflows').mkdir()
            (source / derived_package.TARGET).write_text('name: unchanged static leaf\n')
            (source / 'agents.yml').write_text('unused deployment template\n')
            (source / 'closure.json').write_text('{}')
            (source / 'plugin.yaml').write_text('schema-version: 1\nname: example\nversion: 1.0.0\n'
                'engine-version: 0.2.5\nhosts: [codex, claude]\nskills:\n  - name: dk-config\n'
                '    path: skills/dk-config/SKILL.md\n    workflow: workflows/config.yml\n'
                '    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n'
                'resources: [agents.yml, closure.json]\n')
            class Engine:
                def package_identity(self, *, root):
                    directory = Path(root)
                    descriptor = (directory / 'plugin.yaml').read_bytes()
                    digest = admission.digest({p.relative_to(directory).as_posix():
                        hashlib.sha256(p.read_bytes()).hexdigest() for p in directory.rglob('*') if p.is_file()})
                    return {'digest': digest, 'host_digest': '2' * 64, 'name': 'example', 'version': '1.0.0',
                        'engine_version': '0.2.5', 'skill': 'dk-config', 'workflow':
                        derived_package.TARGET if descriptor.startswith(b'{') else 'workflows/config.yml'}
            engine = Engine()
            context = {'skill': 'dk-config', 'scope': {'original_root': str(source),
                'original_digest': engine.package_identity(root=str(source))['digest'], 'host_digest': '2' * 64}}
            destination, identity = derived_package.stage(context, engine, root / 'retained')
            self.assertTrue((source / 'agents.yml').is_file())
            self.assertFalse((Path(destination) / 'agents.yml').exists())
            import json
            projected = json.loads((Path(destination) / 'plugin.yaml').read_text())
            self.assertEqual(projected['resources'], ['closure.json'])
            self.assertEqual(projected['skills'][0]['workflow'], derived_package.TARGET)
            from cf_workflows import dk_pr_fix
            self.assertTrue(dk_pr_fix.verify_installation(destination))
            self.assertEqual((Path(destination) / derived_package.TARGET).read_bytes(),
                             (source / derived_package.TARGET).read_bytes())
            self.assertEqual((Path(destination) / 'host/main.py').read_bytes(), (source / 'host/main.py').read_bytes())
            self.assertEqual(derived_package.stage(context, engine, root / 'retained'), (destination, identity))
            import shutil
            shutil.rmtree(destination)
            with self.assertRaisesRegex(ValueError, 'missing'):
                derived_package.stage(context, engine, root / 'retained')


class InstallationSource(unittest.TestCase):
    def test_generated_suffixes_preserve_original_sources_and_reject_changed_role_locally(self):
        with tempfile.TemporaryDirectory() as temporary:
            import json
            root = Path(temporary)
            descriptor = ('schema-version: 1\nname: example\nversion: 1.0.0\nengine-version: 0.2.5\n'
                'hosts: [codex, claude]\nskills:\n  - name: dk-config\n'
                '    path: skills/dk-config/SKILL.md\n    workflow: workflows/config.yml\n'
                '    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n'
                'resources: [workflows/]\n')
            original = {'plugin.yaml': descriptor.encode(), 'skills/dk-config/SKILL.md': b'Original entry.\n',
                        'workflows/agents/leaf.yaml': b'name: leaf\n'}
            for name, content in original.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            (root / 'plugin.yaml').write_text(descriptor.replace('hosts: [codex, claude]', 'hosts: [codex]').replace('resources: [workflows/]',
                                      'resources: [workflows/agents/leaf.yaml, generated.json]'))
            (root / 'skills/dk-config/SKILL.md').write_bytes(original['skills/dk-config/SKILL.md'] + b'Generated route.\n')
            record = {'version': 1, 'files': {name: hashlib.sha256(content).hexdigest()
                                              for name, content in original.items()},
                      'descriptor': descriptor, 'entries': {'skills/dk-config/SKILL.md': 'Original entry.\n'}}
            class Captured:
                def read_asset(self, name):
                    if name != 'host/cf_workflows/source-installation.json':
                        raise AssertionError('undeclared asset read')
                    return json.dumps(record).encode()
                def __getattr__(self, name):
                    raise AssertionError('local installation validation called engine operation ' + name)
            transport = installed_sessions.EngineTransport({'skill': 'dk-config', 'scope': {
                'workspace': str(root / 'workspace'), 'request_id': 'source-check'}},
                                                           Captured(), roots={}, install=root)
            self.assertRegex(transport.verify_installation(), r'^[0-9a-f]{64}$')
            (root / 'workflows/agents/leaf.yaml').write_text('name: forged\n')
            with self.assertRaisesRegex(admission.AdmissionError, 'source file differs'):
                transport.verify_installation()


class ExternalState(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.install = self.root / 'installed'
        self.workspace = self.root / 'workspace'
        self.context = {'skill': 'dk-config', 'scope': {'workspace': str(self.workspace),
            'request_id': 'original-request', 'request_digest': '1' * 64}}

    def transport(self, context=None, **kwargs):
        class ClosedEngine:
            def __getattr__(self, name):
                raise AssertionError('constructor called engine operation ' + name)
        return installed_sessions.EngineTransport(context or self.context, ClosedEngine(),
                                                 roots={}, install=self.install, **kwargs)

    def test_xdg_partition_uses_only_canonical_workspace_enclosing_request_and_skill(self):
        state = self.root / 'external state'
        with patch.dict(os.environ, {'XDG_STATE_HOME': str(state)}):
            first = self.transport()
            changed = copy.deepcopy(self.context)
            changed['scope']['request_digest'] = '2' * 64
            changed['request'] = {'logical_run': 'changed', 'repository': 'github.com/other/repository'}
            second = self.transport(changed)
            self.assertEqual(first.retained_root, second.retained_root)
            self.assertEqual(first.retained_root,
                state / 'cf-workflows/installed-sessions' / first.request_key)
            for field, value in (('request_id', 'another-request'), ('workspace', str(self.root / 'another-workspace'))):
                separate = copy.deepcopy(self.context)
                separate['scope'][field] = value
                self.assertNotEqual(self.transport(separate).retained_root, first.retained_root)
            separate = {**self.context, 'skill': 'another-skill'}
            self.assertNotEqual(self.transport(separate).retained_root, first.retained_root)
        self.assertFalse(state.exists())
        self.assertFalse(self.workspace.exists())
        self.assertFalse(self.install.exists())

    def test_home_fallback_is_external_and_constructor_creates_nothing(self):
        home = self.root / 'home'
        with patch.dict(os.environ, {'HOME': str(home), 'XDG_STATE_HOME': ''}):
            transport = self.transport()
            self.assertEqual(transport.retained_root,
                home / '.local/state/cf-workflows/installed-sessions' / transport.request_key)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_relative_linked_and_overlapping_state_paths_reject_before_effects(self):
        real = self.root / 'real'
        real.mkdir()
        alias = self.root / 'alias'
        alias.symlink_to(real, target_is_directory=True)
        file = self.root / 'file'
        file.write_text('not a directory')
        for unsafe in ('relative', alias / 'state', file / 'state', self.workspace, self.workspace / 'state',
                       self.install / 'state', self.root):
            with self.subTest(path=unsafe), self.assertRaises(admission.AdmissionError):
                self.transport(retained_root=unsafe)
        for unsafe in ('relative', str(alias), str(self.workspace / 'state'), str(self.install / 'state')):
            with self.subTest(xdg=unsafe), patch.dict(os.environ, {'XDG_STATE_HOME': unsafe}):
                with self.assertRaises(admission.AdmissionError):
                    self.transport()
        self.assertFalse(self.workspace.exists())
        self.assertFalse(self.install.exists())
        self.assertEqual(list(real.iterdir()), [])


class ExplainRequests(unittest.TestCase):
    """Real explain assignments recompute claims; request reservation still wins."""
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = self.root / 'target'
        self.workspace.mkdir()
        self.context = {'skill': 'dk-config', 'scope': {'workspace': str(self.workspace),
            'original_root': str(dk_pr_fix.INSTALL.resolve()), 'request_id': 'original-request',
            'original_digest': '1' * 64, 'host_digest': '2' * 64, 'request_digest': '3' * 64}}
        self.deployment = {'execution': {'mode': 'container', 'image': 'fixture/helper@sha256:' + 'a' * 64},
                           'agents': {'native': {'provider': admission.CLAUDE_PROVIDER}}}
        self.document = configuration.empty_configuration()
        self.changed = copy.deepcopy(self.document)
        self.changed['scopes'] = [{'id': 'repo', 'selector': {'kind': 'repository', 'id': 'github.com/owner/repo'},
            'options': {}, 'permissions': {'push': True}, 'prompts': [], 'skills': [], 'preferences': []}]
        self.final_tasks = []
        from tests.test_scoped_admission import report
        self.evidence = report(hashlib.sha256((dk_pr_fix.INSTALL / configuration_binding.DEFINITION).read_bytes()).hexdigest())
        self.evidence['selected_role'] = 'native'
        self.evidence['occurrences'][0]['effective_controls']['model'] = 'configured-model'
        owner = self
        class ScopedPort(Port):
            def inspect_plan_pure_v1(self, *, session):
                self.calls.append('pure')
                task = session['intent']['inputs']['input']['assignment']
                if task.get('kind') == 'configuration_entry':
                    owner.final_tasks.append(copy.deepcopy(task))
                    callback = getattr(self, 'on_final_pure', None)
                    if callback:
                        callback(task)
                scope = session['intent']['scope']
                return {**copy.deepcopy(self.evidence),
                    'original_package_digest': scope['original_digest'],
                    'derived_package_digest': session['intent']['derived_digest'],
                    'host_digest': scope['host_digest'], 'request_digest': scope['request_digest'],
                    'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}
            def inspect_plan(self, *, session):
                callback = getattr(self, 'on_configured', None)
                if callback:
                    callback()
                return super().inspect_plan(session=session)
        self.port = ScopedPort()
        self.port.evidence = self.evidence
        for target, replacement in (
            ('cf_workflows.installed_sessions.derived_package.stage',
             lambda *args: (str(self.root / 'derived'), {'digest': '5' * 64, 'engine_version': '0.2.5'})),
            ('cf_workflows.installed_sessions.EngineTransport.verify_installation',
             lambda transport: dk_pr_fix.verify_installation(transport.install))):
            patcher = patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def explain(self, document=None, *, context=None, request=None, retained_root=None):
        transport = installed_sessions.EngineTransport(context or self.context, self.port,
            roots={'repository': self.workspace, dk_pr_fix.INSTALL_ROOT: dk_pr_fix.INSTALL},
            install=dk_pr_fix.INSTALL, retained_root=retained_root)
        return configuration.explain(request=request or {'repository': 'github.com/owner/repo',
                                                        'instructions': 'Explain this configuration.'},
            store=installed_dispatch.SnapshotStore(self.document if document is None else document),
            deployment=self.deployment, repository=self.workspace, transport=transport)

    def test_changed_valid_configuration_and_inputs_cannot_replace_uncertain_original(self):
        for lost in ('before', True):
            retained = self.root / ('before' if lost == 'before' else 'after')
            self.port.calls.clear()
            self.port.run = None
            self.port.lose = lost
            self.final_tasks.clear()
            with self.subTest(lost=lost):
                first = self.explain(retained_root=retained)
                self.assertEqual(first['status'], 'waiting', first)
                original = next((retained / 'sessions').glob('*.json')).read_bytes()
                changed_context = copy.deepcopy(self.context)
                changed_context['scope']['request_digest'] = 'e' * 64
                changed = self.explain(self.changed, context=changed_context, retained_root=retained)
                self.assertEqual(changed['status'], 'blocked', changed)
                self.assertNotEqual(self.final_tasks[0]['claim'], self.final_tasks[1]['claim'])
                changed = self.explain(request={'repository': 'github.com/other/repo',
                                                'instructions': 'Explain these other settings.'},
                                       context=changed_context, retained_root=retained)
                self.assertEqual(changed['status'], 'blocked', changed)
                self.assertNotEqual(self.final_tasks[0]['claim'], self.final_tasks[2]['claim'])
                self.assertEqual(next((retained / 'sessions').glob('*.json')).read_bytes(), original)
                resumed = self.explain(retained_root=retained)
                self.assertEqual(resumed['status'], 'waiting', resumed)
                self.assertEqual(self.port.calls.count('configured'), 1)
                self.assertEqual(self.port.calls.count('start'), 1)
                self.assertEqual(self.port.calls.count('lookup'), 1)

    def test_concurrent_different_explain_claims_share_one_enclosing_request_reservation(self):
        entered, release, second_pure = threading.Event(), threading.Event(), threading.Event()
        def configured():
            entered.set()
            if not release.wait(5):
                raise AssertionError('fixture did not release configured inspection')
        def final_pure(task):
            if threading.current_thread().name == 'changed-explain':
                second_pure.set()
        self.port.on_configured, self.port.on_final_pure = configured, final_pure
        self.port.lose = 'before'
        results = {}
        def invoke(name, document):
            results[name] = self.explain(document, retained_root=self.root / 'shared')
        first = threading.Thread(target=invoke, args=('original', self.document), name='original-explain')
        second = threading.Thread(target=invoke, args=('changed', self.changed), name='changed-explain')
        try:
            first.start()
            self.assertTrue(entered.wait(5))
            second.start()
            self.assertTrue(second_pure.wait(5))
        finally:
            release.set()
            first.join(5)
            if second.ident is not None:
                second.join(5)
        self.assertFalse(first.is_alive() or second.is_alive())
        self.assertEqual(results['original']['status'], 'waiting', results)
        self.assertEqual(results['changed']['status'], 'blocked', results)
        self.assertNotEqual(self.final_tasks[0]['claim'], self.final_tasks[1]['claim'])
        self.assertEqual(self.port.calls.count('configured'), 1)
        self.assertEqual(self.port.calls.count('start'), 1)

    def test_default_execution_retains_state_only_under_external_home(self):
        state = self.root / 'external state'
        self.port.lose = 'before'
        with patch.dict(os.environ, {'XDG_STATE_HOME': str(state)}):
            result = self.explain()
        self.assertEqual(result['status'], 'waiting', result)
        self.assertEqual(len(list(state.rglob('sessions/*.json'))), 1)
        self.assertEqual(list(self.workspace.iterdir()), [])
        self.assertFalse((dk_pr_fix.INSTALL / '.agent-workflow').exists())
